-- Week U4 lane d: the login lifecycle and the session registry. app_users gains four columns (ADD COLUMN only: no
-- rebuild, every id and the rowid high-water mark untouched; the NOT NULL column carries a DDL default because the table
-- holds rows): password_change_required (a joiner's initial credential must be changed), credential_expires_at (an
-- unused initial credential expires), disabled_at / disabled_by (a leaver's login disabled by an approved change).
-- auth_sessions registers every built-in session minted from now on (jti unique), so a leaver's live sessions can be
-- ended on approval. Not borrower-side personal data.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE app_users ADD COLUMN password_change_required boolean default 0 not null;
ALTER TABLE app_users ADD COLUMN credential_expires_at timestamp;
ALTER TABLE app_users ADD COLUMN disabled_at timestamp;
ALTER TABLE app_users ADD COLUMN disabled_by varchar(120);
CREATE TABLE auth_sessions (id integer, jti varchar(64) not null, subject varchar(120) not null,
    username varchar(80), kind varchar(20) not null, issued_at timestamp not null, expires_at timestamp not null,
    ended_at timestamp, ended_by varchar(120), ended_reason varchar(200), primary key (id));
CREATE UNIQUE INDEX ux_auth_sessions_jti on auth_sessions (jti);
CREATE INDEX idx_auth_sessions_subject on auth_sessions (subject, expires_at);
