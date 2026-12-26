-- BDB week 4 lane e (Theme T3): a Sharia re-review after the credit decision is a decision-local round. kind is
-- AMENDMENT (with amendment_id: the facility amendment the board reviews) or REREVIEW (the deal as it stands); NULL is
-- the week-3 LIFECYCLE round the workflow engine votes on. concession_fingerprint pins the APPROVED pricing concessions
-- (concession-fingerprint/1) every round now reviews; NULL on a week-3 row. Nullable columns, no backfill.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE sharia_reviews ADD COLUMN kind varchar(20);
ALTER TABLE sharia_reviews ADD COLUMN amendment_id bigint;
ALTER TABLE sharia_reviews ADD COLUMN concession_fingerprint varchar(80);
CREATE INDEX idx_sharia_reviews_amendment on sharia_reviews (amendment_id);
