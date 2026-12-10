-- V99.6.7 — the last change to a covenant after it was created, and who made it.
--
-- Version: decision-service's highest migration on disk is V99.5 (and V97 burns everything beneath it).
-- Flyway runs with out-of-order=false and validate-on-migrate=true, so a version sorting below an applied
-- one is a hard startup failure. V99.6.7 sorts strictly above V99.5 and strictly below the ledger's next
-- reserved decision entry (REVIEW-ASSESSMENT (i)#9: phase 1 V99.10), so it burns none of the ledger; the
-- third part distinguishes it from a parallel unit's likely V99.6. Renumber it only while it has not been
-- applied anywhere.
--
-- Shape: two NULLABLE ADD COLUMNs on the populated covenants table. No NOT NULL, so no DDL default is
-- needed, and no rebuild, so every existing column, the idx_covenant_app index and the rowid high-water
-- mark are untouched.
--
-- Semantics: stamped by CovenantService on every change to a covenant AFTER its creation (today: the
-- deactivation, which stops its monitoring). NULL means "not changed since it was created" — the
-- creation itself is created_at / created_by — or changed before this stamp existed. Nothing here
-- backfills: a pre-existing deactivation is on the append-only audit trail (COVENANT_DEACTIVATED), and
-- a value back-derived into this column would be invented evidence.

ALTER TABLE covenants ADD COLUMN updated_at timestamp;
ALTER TABLE covenants ADD COLUMN updated_by varchar(255);
