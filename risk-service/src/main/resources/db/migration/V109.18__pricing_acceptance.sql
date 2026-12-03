-- D-L2 option (d), owner decision 2026-12-03: a named HUMAN accepts the deal's PRICE OF RECORD.
--
-- WHY: the price is a deterministic engine run (POST /api/risk/{ref}/pricing), so the workflow's PRICING stage had
--   no recorded person's act to close on: behind a later credit decision it sat as a gap (GAP_BEHIND_ACT with
--   catch-up OFF, a labelled SKIPPED/NOT_RECORDED retirement on run-all.sh). POST /api/risk/{ref}/pricing/accept
--   records that act on the pricing row itself; workflow-service re-reads it from GET /api/risk/{ref}
--   (pricing.accepted / acceptedBy / acceptedAt) and closes PRICING COMPLETE/EVIDENCED, attributed to that person.
--
-- SHAPE: ADD COLUMN only, NULLABLE, no DDL default, no backfill. Every existing pricing row stays NULL, which reads
--   as "not accepted": nobody accepted it, and inventing an acceptor would invent the accountability these columns
--   exist to record. A re-price writes a NEW row (NULL here), so an acceptance is never carried to a new figure. No
--   figure column is touched; no index is involved.
--
-- VERSION: V109.18 — strictly above risk-service's highest (V109.16), and below V109.20 / V109.30, which
--   docs/REVIEW-ASSESSMENT.md's migration ledger reserves for plan phases 3c and 3e (both sort above this file, so
--   either may still apply after it). V109.17 is left free for a parallel unit.
ALTER TABLE pricing_results ADD COLUMN accepted_by varchar(255);
ALTER TABLE pricing_results ADD COLUMN accepted_at timestamp;
