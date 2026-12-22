-- Theme R (BDB week 2, lane e): built-in sign-in hardening and API client credentials. New tables only.
--   login_events            one row per sign-in success / failure / lockout / unlock / logout / step-up and per
--                           client-credentials token issued or refused: who, from where (source address, user
--                           agent), why. Never a password, a token or a client secret.
--   login_lockouts          one row per username that has failed: the failure count in the current window and
--                           the lock, if any, with who lifted it and why.
--   api_client_credentials  one row per registered API client (the API_CLIENT master): the PBKDF2 hash of its
--                           secret (shown once, never stored in clear), when and by whom it was issued, and its
--                           revocation.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE login_events (id integer, event_type varchar(32) not null, username varchar(80), actor_key varchar(120),
    client_id varchar(64), reason varchar(64), source_address varchar(64), peer_address varchar(64),
    user_agent varchar(256), occurred_at timestamp not null, primary key (id));
CREATE INDEX idx_login_events_user on login_events (username);
CREATE INDEX idx_login_events_actor on login_events (actor_key);
CREATE INDEX idx_login_events_at on login_events (occurred_at);
CREATE INDEX idx_login_events_client on login_events (client_id);
CREATE TABLE login_lockouts (id integer, username varchar(80) not null, failure_count integer default 0 not null,
    window_started_at timestamp, locked_at timestamp, locked_until timestamp, unlocked_at timestamp,
    unlocked_by varchar(120), unlock_reason varchar(500), updated_at timestamp, primary key (id));
CREATE UNIQUE INDEX idx_login_lockouts_user on login_lockouts (username);
CREATE TABLE api_client_credentials (id integer, client_id varchar(64) not null, secret_hash varchar(200),
    secret_issued_at timestamp, secret_issued_by varchar(120), revoked_at timestamp, revoked_by varchar(120),
    revoke_reason varchar(500), last_token_at timestamp, primary key (id));
CREATE UNIQUE INDEX idx_api_client_credentials_client on api_client_credentials (client_id);
