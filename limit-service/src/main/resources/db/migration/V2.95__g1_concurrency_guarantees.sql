-- G1 (PostgreSQL profile): the uniqueness the entities DECLARE, put into the database — on BOTH migration lines.
--
-- Each index below is declared on its entity (@Index(unique = true) / @UniqueConstraint) but was never in the physical
-- schema (Hibernate issues no DDL here), so the only thing keeping it true was "read, then insert" in application code
-- -- which SQLite's single writer (Hikari pool 1) serialised, and PostgreSQL with a larger pool does not. The service
-- code now also takes a transaction-scoped advisory lock on the key on PostgreSQL (com.helix.common.db.KeyedLock), so
-- a concurrent duplicate waits and reads the first; these indexes are the database's own backstop on both stores.
--
-- ALREADY-DUPLICATED ROWS (a database that predates this): a CREATE UNIQUE INDEX over duplicates is a hard Flyway
-- startup failure, and deleting rows would destroy evidence. Every SURPLUS row (all but the earliest id of a key) is
-- kept, its key suffixed '#G1DUP<id>' so the index can hold, and the rename recorded in g1_unique_quarantine (table,
-- row id, column, original and new value). On a clean database — every deployment where the read-then-insert held —
-- each step touches 0 rows and this migration is just the indexes.
--
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.

CREATE TABLE IF NOT EXISTS g1_unique_quarantine (
    id             integer primary key,
    table_name     varchar(80) not null,
    row_id         integer not null,
    column_name    varchar(80) not null,
    original_value varchar(500),
    new_value      varchar(520),
    quarantined_at timestamp not null default CURRENT_TIMESTAMP,
    reason         varchar(300) not null default 'surplus duplicate key renamed when the G1 unique index was created'
);

-- notifications: a notification is enqueued once per (event, subject, dedupe key): NotificationService reads the key, then inserts
INSERT INTO g1_unique_quarantine (table_name, row_id, column_name, original_value, new_value)
SELECT 'notifications', t.id, 'idempotency_key', t.idempotency_key, t.idempotency_key || '#G1DUP' || t.id
  FROM notifications t
 WHERE t.idempotency_key IS NOT NULL
   AND EXISTS (SELECT 1 FROM notifications e WHERE e.idempotency_key = t.idempotency_key AND e.id < t.id);
UPDATE notifications SET idempotency_key = idempotency_key || '#G1DUP' || id
 WHERE id IN (SELECT q.row_id FROM g1_unique_quarantine q WHERE q.table_name = 'notifications' AND q.column_name = 'idempotency_key'
                AND q.new_value = notifications.idempotency_key || '#G1DUP' || notifications.id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_notify_idem ON notifications (idempotency_key);

-- crm_write_back: one CRM write-back per case and day: CrmWriteBackService reads the key, then inserts
INSERT INTO g1_unique_quarantine (table_name, row_id, column_name, original_value, new_value)
SELECT 'crm_write_back', t.id, 'idempotency_key', t.idempotency_key, t.idempotency_key || '#G1DUP' || t.id
  FROM crm_write_back t
 WHERE t.idempotency_key IS NOT NULL
   AND EXISTS (SELECT 1 FROM crm_write_back e WHERE e.idempotency_key = t.idempotency_key AND e.id < t.id);
UPDATE crm_write_back SET idempotency_key = idempotency_key || '#G1DUP' || id
 WHERE id IN (SELECT q.row_id FROM g1_unique_quarantine q WHERE q.table_name = 'crm_write_back' AND q.column_name = 'idempotency_key'
                AND q.new_value = crm_write_back.idempotency_key || '#G1DUP' || crm_write_back.id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_crm_idem ON crm_write_back (idempotency_key);

-- query_threads: a query thread's reference names one thread
INSERT INTO g1_unique_quarantine (table_name, row_id, column_name, original_value, new_value)
SELECT 'query_threads', t.id, 'query_ref', t.query_ref, t.query_ref || '#G1DUP' || t.id
  FROM query_threads t
 WHERE t.query_ref IS NOT NULL
   AND EXISTS (SELECT 1 FROM query_threads e WHERE e.query_ref = t.query_ref AND e.id < t.id);
UPDATE query_threads SET query_ref = query_ref || '#G1DUP' || id
 WHERE id IN (SELECT q.row_id FROM g1_unique_quarantine q WHERE q.table_name = 'query_threads' AND q.column_name = 'query_ref'
                AND q.new_value = query_threads.query_ref || '#G1DUP' || query_threads.id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_query_ref ON query_threads (query_ref);

-- country_limits: one limit per country (upsert: read, then insert)
INSERT INTO g1_unique_quarantine (table_name, row_id, column_name, original_value, new_value)
SELECT 'country_limits', t.id, 'country', t.country, t.country || '#G1DUP' || t.id
  FROM country_limits t
 WHERE t.country IS NOT NULL
   AND EXISTS (SELECT 1 FROM country_limits e WHERE e.country = t.country AND e.id < t.id);
UPDATE country_limits SET country = country || '#G1DUP' || id
 WHERE id IN (SELECT q.row_id FROM g1_unique_quarantine q WHERE q.table_name = 'country_limits' AND q.column_name = 'country'
                AND q.new_value = country_limits.country || '#G1DUP' || country_limits.id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_country ON country_limits (country);

-- department_limits: one limit per country and department (upsert: read, then insert)
INSERT INTO g1_unique_quarantine (table_name, row_id, column_name, original_value, new_value)
SELECT 'department_limits', t.id, 'department', t.department, t.department || '#G1DUP' || t.id
  FROM department_limits t
 WHERE t.country IS NOT NULL AND t.department IS NOT NULL
   AND EXISTS (SELECT 1 FROM department_limits e WHERE e.country = t.country AND e.department = t.department AND e.id < t.id);
UPDATE department_limits SET department = department || '#G1DUP' || id
 WHERE id IN (SELECT q.row_id FROM g1_unique_quarantine q WHERE q.table_name = 'department_limits' AND q.column_name = 'department'
                AND q.new_value = department_limits.department || '#G1DUP' || department_limits.id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_dept ON department_limits (country, department);
