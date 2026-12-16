-- The INBOUND idempotency guarantee, put into the database.
--
-- com.helix.common.ingest.IngestionRecord has always DECLARED
--     @UniqueConstraint(name = "uq_ingest_source_key", columnNames = {"source","idempotencyKey"})
-- and CLAUDE.md presents the canonical connector contract as "IngestionGuard (idempotent on
-- (source, idempotencyKey))" — the guarantee every connector, and every foreign system told to
-- replay safely, relies on. But Hibernate issues NO DDL here (ddl-auto: none; Flyway owns the
-- schema), so that constraint lived only in JPA metadata: nothing in any service's physical
-- schema refused a second row for the same (source, idempotency_key). The only thing standing
-- between a retried or concurrent delivery and a double-ingest was IngestionGuard's
-- read-then-insert in application code. The outbound half of the story had exactly the same hole
-- (export_batches carries a NON-unique idx_export_key) — it is reported, not silently widened
-- here, because this migration owns the ingest table only.
--
-- ALREADY-DUPLICATED ROWS. CREATE UNIQUE INDEX fails outright if the table already holds a
-- duplicate pair, and a failed migration is a hard Flyway startup failure — the deployment would
-- not come up. They are therefore neither ignored (that would keep the guarantee fictional) nor
-- deleted silently (an ingestion record is evidence of an accepted delivery): every SURPLUS row is
-- copied into ingestion_record_duplicates, with the reason recorded, and then removed from
-- ingestion_records. The EARLIEST row of each pair survives — it is the delivery whose payload was
-- actually applied to the domain; the later ones are by definition the replays the guard should
-- have refused. On a clean database (every deployment where the guard did its job) both statements
-- touch 0 rows and this migration is just the index.
--
-- Note on ids: deleting a surplus row with the highest id lowers the table's rowid high-water mark,
-- so a future insert can reuse that id. Nothing references ingestion_records.id (no FK, and the
-- ingest Result carries canonicalRef, not the id), so the quarantine table keeps the original id in
-- its own ORIGINAL_ID column rather than as its primary key — a quarantined row stays readable and
-- can never be confused with a live row that later took the same id.

CREATE TABLE IF NOT EXISTS ingestion_record_duplicates (
    id                integer primary key,
    original_id       integer not null,
    source            varchar(40) not null,
    idempotency_key   varchar(200) not null,
    canonical_ref     varchar(120),
    summary           varchar(500),
    received_at       timestamp,
    quarantined_at    timestamp not null default CURRENT_TIMESTAMP,
    quarantine_reason varchar(300) not null default 'surplus (source, idempotency_key) delivery quarantined when uq_ingest_source_key was created'
);

INSERT INTO ingestion_record_duplicates (original_id, source, idempotency_key, canonical_ref, summary, received_at)
SELECT r.id, r.source, r.idempotency_key, r.canonical_ref, r.summary, r.received_at
  FROM ingestion_records r
 WHERE EXISTS (SELECT 1 FROM ingestion_records earlier
                WHERE earlier.source = r.source
                  AND earlier.idempotency_key = r.idempotency_key
                  AND earlier.id < r.id);

DELETE FROM ingestion_records
 WHERE EXISTS (SELECT 1 FROM ingestion_records earlier
                WHERE earlier.source = ingestion_records.source
                  AND earlier.idempotency_key = ingestion_records.idempotency_key
                  AND earlier.id < ingestion_records.id);

-- "IF NOT EXISTS" is required, not a convenience. The adopted-deployment path in CLAUDE.md
-- re-stamps a populated database at its baseline and re-applies everything above it, so this
-- migration legitimately re-runs against a database whose table ALREADY carries the index --
-- which is exactly what scripts/e2e_r10l_revolving_migration.py does, and without this clause
-- the duplicate-name error aborts startup there.
--
-- Skipping cannot leave the guarantee silently unenforced, which was the original worry: the
-- index name is owned by this migration alone, and IngestionGuaranteeCheck.probe() reads the
-- catalogue at runtime and answers NOT_ENFORCED for an index that is missing, non-unique,
-- partial, or on the wrong columns. A skip that left the wrong shape in place is therefore
-- reported by the probe and fails the first section of e2e_ingest_idempotency -- the check
-- lives where it can see the truth, instead of in a DDL clause that can only see a name.
CREATE UNIQUE INDEX IF NOT EXISTS uq_ingest_source_key ON ingestion_records (source, idempotency_key);
