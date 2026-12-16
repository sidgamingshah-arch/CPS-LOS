-- D7 — publish the advisory overlays' own drafting flag.
--
-- RagAssessment and MacroImpactAssessment are returned straight from AdvisoryController (POST and
-- the GET history), so the screen reads these rows directly. Both already carried `advisory`, which
-- is TRUE on every row and therefore says nothing about whether a model was involved; the services
-- observe `llmDrafted` and stamp audit.advisory(llmDrafted, ..) with it, and simply did not publish
-- it. Without the column the history endpoint cannot answer the question at all, so the chip either
-- over-claimed AI on the shipped provider=none default or under-claimed DETERMINISTIC on a
-- configured one.
--
-- SHAPE: ADD COLUMN, NOT NULL WITH A DDL DEFAULT. SQLite refuses "ADD COLUMN ... NOT NULL" with no
-- default on a table that already holds rows, and these tables do. `0` is the truthful backfill
-- rather than a convenience: every row written before this column existed was written on a
-- deployment whose llm provider is `none` by default, and a row drafted by a model would have its
-- model id inside factors/contributions — nothing is being guessed about a run we cannot see, the
-- deterministic branch is what the absent prose attests to.
--
-- Version: risk-service is at V108 (V108__projection_versions.sql). V108.10 sorts strictly ABOVE
-- that floor; `out-of-order` is false and `validate-on-migrate` true in this service's
-- application.yml, so a version below an applied one would be a hard startup failure, and the dotted
-- form leaves room for parallel work above the same floor.

ALTER TABLE rag_assessments ADD COLUMN llm_drafted boolean DEFAULT 0 NOT NULL;
ALTER TABLE macro_impact_assessments ADD COLUMN llm_drafted boolean DEFAULT 0 NOT NULL;
