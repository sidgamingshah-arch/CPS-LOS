-- V99.5 — CPT generated_by backfill + persisted annexure section provenance.
--
-- Version: decision-service's floor is V99 (aicam_memo_narrative). This sorts above V99 and above
-- the V99.1 claimed in parallel by the DoA-committee unit, and below the Phase-1 reservation V99.10.
-- Flyway runs with out-of-order=false and validate-on-migrate=true here, so V99.1 and V99.5 must
-- both be merged before ANY database applies either of them: a database that applied V99.5 first
-- would refuse V99.1 at startup.
--
-- Shape: one NULLABLE ADD COLUMN and one derived UPDATE. No table rebuild, no NOT NULL, no index
-- touched, no id moved.
--
-- (a) annexures.section_provenance — who wrote each section's current content, as JSON
--     {sectionKey: {source, llmDrafted, by, at[, model]}}. NULL on every existing row, and NULL is
--     the truthful value: provenance was not recorded when those sections were written, so nothing
--     is invented for them. The service reads NULL as "no entry", i.e. NOT STATED.

ALTER TABLE annexures ADD COLUMN section_provenance clob;

-- (b) client_planning_templates.generated_by. Until the column was made to follow the run
--     (0555ed8), every CPT row was written 'ai:cpt-generator' unconditionally, including every run on
--     the shipped provider=none default where no model was called. No row is rewritten on a guess:
--     the value is DERIVED from that row's own CPT_GENERATED event in this service's audit_events
--     (subject_type 'Counterparty', subject_id = the row's counterparty_reference, detail.version =
--     the row's version).
--
--     Why the event is evidence and not merely present: the CPT_GENERATED detail has carried
--     "version" on every version of the generator (168fb6a onward), and has carried
--     "llmDrafted": true exactly when a model drafted the narrative since the LLM path itself was
--     introduced (1dd8eb8 — the key arrived in the same change as the model call, so no run before
--     it can have been model-drafted). So, per row:
--       an event whose detail says llmDrafted true    -> 'ai:cpt-generator'   (unchanged)
--       an event without llmDrafted                   -> 'engine:cpt-generator'
--       no matching event (trail pruned / unreadable) -> 'unstated:cpt-generator'
--     A row with both kinds of event for one version (not producible by the generator) keeps 'ai:'.
--
--     audit_events.detail is a nullable clob and nothing constrains it to valid JSON. SQLite's
--     json_extract RAISES "malformed JSON" on a non-JSON argument, and one bad legacy row would then
--     abort the migration, which under validate-on-migrate is a hard startup failure. Every JSON read
--     is therefore guarded by json_valid inside a CASE (evaluated lazily, so json_extract / json_type
--     never see an invalid argument whatever order the planner evaluates the WHERE terms in). An
--     event with unreadable detail cannot prove a version match, so it counts as no event.
--
--     Only rows still reading 'ai:cpt-generator' are touched. Rows already 'engine:cpt-generator'
--     (written after the fix) and every other column are left exactly as they are.

UPDATE client_planning_templates
SET generated_by = CASE
    WHEN EXISTS (
        SELECT 1 FROM audit_events e
        WHERE e.event_type = 'CPT_GENERATED'
          AND e.subject_type = 'Counterparty'
          AND e.subject_id = client_planning_templates.counterparty_reference
          AND (CASE WHEN json_valid(e.detail)
                    THEN CAST(json_extract(e.detail, '$.version') AS INTEGER) END)
              = client_planning_templates.version
          AND (CASE WHEN json_valid(e.detail)
                    THEN json_type(e.detail, '$.llmDrafted') END) = 'true'
    ) THEN 'ai:cpt-generator'
    WHEN EXISTS (
        SELECT 1 FROM audit_events e
        WHERE e.event_type = 'CPT_GENERATED'
          AND e.subject_type = 'Counterparty'
          AND e.subject_id = client_planning_templates.counterparty_reference
          AND (CASE WHEN json_valid(e.detail)
                    THEN CAST(json_extract(e.detail, '$.version') AS INTEGER) END)
              = client_planning_templates.version
    ) THEN 'engine:cpt-generator'
    ELSE 'unstated:cpt-generator'
END
WHERE generated_by = 'ai:cpt-generator';
