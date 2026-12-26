-- Week U5 (lane e): personal dashboards — one row per (owner, dashboard key), read, edited and deleted only by its
-- owner. owner_key is the canonical, lower-cased owner name; the unique index on (owner_key, dashboard_key) answers a
-- concurrent second create 409 on PostgreSQL (the KeyedLock "personal-dashboard" serialises the per-owner cap).
-- A new table only (no existing row is touched). Twin of the PostgreSQL line (same version, same description).
CREATE TABLE personal_dashboards (id integer, owner varchar(200) not null, owner_key varchar(200) not null,
    dashboard_key varchar(60) not null, title varchar(120) not null, definition varchar(16000) not null,
    definition_sha256 varchar(64) not null, version integer not null, created_at timestamp not null,
    updated_at timestamp not null, primary key (id));
CREATE UNIQUE INDEX uq_personal_dashboard_owner_key on personal_dashboards (owner_key, dashboard_key);
CREATE INDEX idx_personal_dashboards_owner on personal_dashboards (owner_key);
