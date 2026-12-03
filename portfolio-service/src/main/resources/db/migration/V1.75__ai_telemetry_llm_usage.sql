-- Theme C4 (AI telemetry): the usage ledger states, per call, whether a model was called, the operator's label for
-- the model (the LLM_PRICE master prices calls by provider + this label, never by the provider's model identifier),
-- the kind of an abstention, and the confidence the capability reported for its output.
-- model_call: false for provider none, an egress refusal, a fenced replay and an abstention decided with no model call.
-- All nullable: a row written before this migration has no truthful value for any of them.
ALTER TABLE llm_usage ADD COLUMN model_call boolean;
ALTER TABLE llm_usage ADD COLUMN model_label varchar(80);
ALTER TABLE llm_usage ADD COLUMN abstention_kind varchar(40);
ALTER TABLE llm_usage ADD COLUMN confidence float;
