-- Rule-pack sign-off governance for the PD configuration engine (step 3b, config half;
-- REVIEW-ASSESSMENT (f) + corrections (i)#13/#14).
--
-- VERSION. config-service's floor was V1.5; this unit owns V2 (migration ledger, (i)#9). Flyway runs
-- with out-of-order=false and validate-on-migrate=true, so the NEXT config-service migration must be
-- numbered strictly above V2 -- a V1.x added later is a hard startup failure on every database that
-- has applied this one.
--
-- WHAT IT ADDS. Four NULLABLE columns on rule_packs and one lookup index. Every column is nullable
-- with NO default, deliberately: none of them has a truthful value for a row that already exists, and
-- inventing one would make the stale guard and the preview gate lie about history.
--
--   based_on_version  The line's head when this version was drafted: the highest ACTIVE version of
--                     the same (jurisdiction, type). 0 = the line had no active pack (a new line).
--                     NULL = drafted before V2, so the base was never recorded; the activating
--                     sign-off then falls back to version order + activation time for that row
--                     (ConfigService "legacy" stale rule). The ACTIVATING sign-off is refused 409 when
--                     the head has moved since, which closes the last-signer-wins revert.
--   preview_ack_by    Who recorded viewing risk-service's Calibration Impact Preview for this
--   preview_ack_at    version, when, and the sha256 of the preview body they saw. NULL = none was
--   preview_sha256    recorded. A model-risk sign-off of an inactive RATING_PD_MAP needs the
--                     SIGNER's own recorded acknowledgement.
--
-- SHAPE. ADD COLUMN only: no table rebuild, so every id and the rowid high-water mark are untouched
-- and idx_rulepack_lookup is untouched. Verified over live rows by scripts/e2e_pd_calibration.py
-- section I1 (a copy of a populated config.db reversed to the pre-V2 shape, then booted on this jar).
--
-- NOT IDEMPOTENT, and that is deliberate: SQLite has no ADD COLUMN IF NOT EXISTS. A harness that
-- deletes config.db's Flyway history while KEEPING these columns would fail startup with
-- "duplicate column name"; none does today (section I1 drops the columns before re-applying).

ALTER TABLE rule_packs ADD COLUMN based_on_version integer;
ALTER TABLE rule_packs ADD COLUMN preview_ack_by varchar(120);
ALTER TABLE rule_packs ADD COLUMN preview_ack_at timestamp;
ALTER TABLE rule_packs ADD COLUMN preview_sha256 varchar(64);

-- risk-service reads a (possibly inactive) draft by pack code + version for its impact preview
-- (GET /api/rulepacks/lookup?code=&version=). Not unique: uniqueness of (code, version) is enforced
-- by the authoring path, and a legacy duplicate must not abort this migration.
CREATE INDEX IF NOT EXISTS idx_rulepack_code_version ON rule_packs (code, version);
