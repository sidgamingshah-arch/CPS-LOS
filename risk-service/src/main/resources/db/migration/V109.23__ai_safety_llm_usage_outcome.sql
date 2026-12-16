-- Theme C1-C3 (AI safety): the usage ledger records what the one model boundary made of each call.
-- outcome: ANSWERED | ABSTAINED | QUARANTINED | EGRESS_REFUSED | FAILED | NOT_CONFIGURED (null on older rows).
-- safety_flags: injection signals in / out, abstention, egress (helix-common LlmSafety.ledgerFlags).
-- Both nullable: a row written before this migration has no truthful value for either.
ALTER TABLE llm_usage ADD COLUMN outcome varchar(24);
ALTER TABLE llm_usage ADD COLUMN safety_flags varchar(200);
