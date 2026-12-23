-- Theme O (BDB week 3, lane c): one language preference per actor. A caller reads and writes only their own row
-- (config-service PreferenceService, KeyedLock "user-preference"); the unique index is the database guarantee of one
-- row per actor on both lines. A new table only. Not borrower-side personal data (a bank user's UI language).
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE user_preferences (id integer, actor varchar(120) not null, language varchar(8) not null,
    updated_at timestamp not null, updated_by varchar(120) not null, primary key (id));
CREATE UNIQUE INDEX uq_user_preferences_actor on user_preferences (actor);
