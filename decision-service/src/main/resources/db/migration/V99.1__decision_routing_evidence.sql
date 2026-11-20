-- V99.1 — the routing evidence of a credit decision (P0-3d) and the DoA exposure it was routed on (5.5-3(a)).
--
-- Version: claimed by the DoA / committee unit, matching the REVIEW-ASSESSMENT (i)#9 ledger entry
-- "decision 0B V99.1 (P0-3d)". decision-service's highest migration on disk was V99
-- (aicam_memo_narrative), and V97 burns everything beneath it. Flyway runs with out-of-order=false and
-- validate-on-migrate=true, so a version sorting below an applied one is a hard startup failure; V99.1
-- sorts strictly above V99.
--
-- Shape: six NULLABLE ADD COLUMNs on the populated credit_decisions table. No NOT NULL, so no DDL default
-- is needed, and no rebuild, so every existing column, index (idx_decision_app) and the rowid high-water
-- mark are untouched.
--
-- NULL is the truthful value on every pre-existing row: those decisions were routed on the application's
-- requested amount with nothing recording the basis, the pack version, the rule text or the decision
-- mode. Nothing here backfills them — a back-derived "basis" would be invented evidence. There is
-- deliberately no proposal_version column ((i)#10: the one proposal pin is defined in phase 3d).

-- The exposure the DoA matrix was evaluated on, in the decision's currency.
ALTER TABLE credit_decisions ADD COLUMN routed_exposure float;

-- How that exposure was formed: basis, currency, FX source and one entry per facility (JSON).
ALTER TABLE credit_decisions ADD COLUMN routing_basis clob;

-- The DOA_MATRIX pack the routing was resolved under.
ALTER TABLE credit_decisions ADD COLUMN doa_pack_code varchar(80);
ALTER TABLE credit_decisions ADD COLUMN doa_pack_version integer;

-- The matched tier's rule text.
ALTER TABLE credit_decisions ADD COLUMN rule_applied varchar(500);

-- COMMITTEE | SINGLE_SIGNATORY.
ALTER TABLE credit_decisions ADD COLUMN decision_mode varchar(40);
