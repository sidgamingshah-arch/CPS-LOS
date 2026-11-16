-- Unit 4 — withdrawal authority for generated documents.
--
-- Withdrawing a CONFIRMED / ISSUED document unwinds a completed two-human sign-off (generate by
-- one named human, confirm by a different one). The withdrawal therefore records its own named
-- human, the instant, and the mandatory reason, so the unwind is auditable from the row itself.
--
-- All three columns are NULLABLE on purpose: a document that was never withdrawn has NO withdrawal,
-- and an absent withdrawal must never read as a withdrawal by an unnamed actor at the epoch. No
-- DDL default is supplied for the same reason (and none is needed: NOT NULL is not asserted).
-- No index is added — withdrawal is read per-document, and generated_documents already carries
-- idx_gendoc_status for status-filtered lookups.
ALTER TABLE generated_documents ADD COLUMN withdrawn_by varchar(255);
ALTER TABLE generated_documents ADD COLUMN withdrawn_at timestamp;
ALTER TABLE generated_documents ADD COLUMN withdraw_reason varchar(500);
