-- KNOWN-DEFECTS D7 residue: a committed DocumentVersion recorded NO model authorship, so the Doc
-- Versions screen could not say whether a version's content was model-drafted (it rendered the
-- honest third state, PROVENANCE NOT STATED, on every version).
--
-- Two NULLABLE columns, no default, NO backfill:
--   model_drafted          the producing GeneratedDocument's OWN isModelAuthored() at commit time,
--                          written once with the content columns and never rewritten.
--   drafted_by_capability  the governed capability whose run produced the snapshot (doc-generator).
--
-- Every pre-existing row stays NULL on both, which the API serves as modelDrafted = null and the
-- screen renders as PROVENANCE NOT STATED. Nothing truthful can be derived for those rows: a version
-- snapshots html + clause_order but not the clause rows, and the source document a version points at
-- may have gained a polished clause AFTER the commit — reading it now would be provenance taken off an
-- object that has moved on since. (REVIEW-ASSESSMENT (h) #1: legacy rows are labelled, not re-seeded.)
--
-- ADD COLUMN only: no rebuild, so every index on document_versions (including the
-- ux_docver_chain_version UNIQUE) and every row id is untouched. Numbered above decision-service's
-- floor (V99.7.40); a dotted version so parallel work above that floor is not crowded.
ALTER TABLE document_versions ADD COLUMN model_drafted boolean;
ALTER TABLE document_versions ADD COLUMN drafted_by_capability varchar(60);
