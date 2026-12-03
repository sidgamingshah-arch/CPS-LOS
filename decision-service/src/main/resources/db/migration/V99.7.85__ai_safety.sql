-- Theme C1-C3 (AI safety).
-- The usage ledger records what the one model boundary made of each call:
--   outcome: ANSWERED | ABSTAINED | QUARANTINED | EGRESS_REFUSED | FAILED | NOT_CONFIGURED (null on older rows);
--   safety_flags: injection signals in / out, abstention, egress (helix-common LlmSafety.ledgerFlags).
ALTER TABLE llm_usage ADD COLUMN outcome varchar(24);
ALTER TABLE llm_usage ADD COLUMN safety_flags varchar(200);
-- A covenant extraction and a commentary draft keep the boundary's observation of the run that produced them
-- (injection suspected in the text, the model's answer withheld, an abstention, an egress refusal). JSON map;
-- nullable (no truthful value exists for a row written before this migration). A covenant extraction may now
-- also carry status ABSTAINED (fits the existing varchar(20)): a stated abstention, never confirmable.
ALTER TABLE covenant_extractions ADD COLUMN prompt_safety varchar(2000);
ALTER TABLE proposal_commentary ADD COLUMN prompt_safety varchar(2000);
