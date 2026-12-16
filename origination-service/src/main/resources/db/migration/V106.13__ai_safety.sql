-- Theme C1-C3 (AI safety).
-- The usage ledger records what the one model boundary made of each call:
--   outcome: ANSWERED | ABSTAINED | QUARANTINED | EGRESS_REFUSED | FAILED | NOT_CONFIGURED (null on older rows);
--   safety_flags: injection signals in / out, abstention, egress (helix-common LlmSafety.ledgerFlags).
ALTER TABLE llm_usage ADD COLUMN outcome varchar(24);
ALTER TABLE llm_usage ADD COLUMN safety_flags varchar(200);
-- A doc-intel extraction keeps the boundary's observation of the run that produced it (injection suspected in
-- the document, the model's answer withheld, the model abstained, the endpoint refused by the egress
-- allow-list) so the Document Intelligence screen can show it on every later read. JSON map; nullable (no
-- truthful value exists for a row written before this migration).
ALTER TABLE doc_extractions ADD COLUMN prompt_safety varchar(2000);
