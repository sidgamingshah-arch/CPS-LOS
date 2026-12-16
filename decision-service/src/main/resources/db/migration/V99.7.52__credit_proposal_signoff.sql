-- D-L2 option (d), owner decision 2026-12-03: a named HUMAN signs off the deal's credit proposal of record.
--
-- WHY: a generated proposal (POST /api/decisions/{ref}/credit-proposal/generate) recorded who generated it but no
--   person's sign-off, so the workflow's CREDIT_PROPOSAL stage usually had no act to close on: behind a later credit
--   decision it sat as a gap (GAP_BEHIND_ACT with catch-up OFF, SKIPPED/NOT_RECORDED on run-all.sh).
--   POST /api/decisions/{ref}/credit-proposal/sign-off records that act on the latest version; workflow-service
--   re-reads it from GET /api/decisions/{ref}/credit-proposal (signedOff / signedOffBy / signedOffAt) and closes
--   CREDIT_PROPOSAL COMPLETE/EVIDENCED, attributed to the signer.
--
-- SHAPE: ADD COLUMN only, NULLABLE, no DDL default, no backfill. Every existing version stays NULL, which reads as
--   "not signed off": nobody signed it, and inventing a signer would invent the accountability these columns exist
--   to record. A re-generate writes a NEW version (NULL here), so a signature never covers a document its signer did
--   not read. The html / markdown / citations columns are never rewritten; idx_proposal_app is untouched.
--
-- VERSION: V99.7.52 — strictly above decision-service's highest (V99.7.49; its floor is permanently above V97), and
--   below V99.10 / V99.20 / V99.30 / V99.40, which docs/REVIEW-ASSESSMENT.md's migration ledger reserves (Flyway
--   compares 99.7.52 < 99.10 part by part, so those may still apply after it). V99.7.50 / .51 are left free for a
--   parallel unit.
ALTER TABLE credit_proposals ADD COLUMN signed_off_by varchar(255);
ALTER TABLE credit_proposals ADD COLUMN signed_off_at timestamp;
