-- PD configuration engine, risk half (step 3b): every rating pins the calibration it was rated under.
--
-- WHAT: nullable pin columns on `ratings` and `rating_history` naming the RATING_PD_MAP / LGD_MAP /
--   SCORECARD pack code + version the row was produced under, the model-of-record key + version
--   where one set the grade, and the calibration source + ref (e.g. AUTOSCORING + the module's
--   revision id). `pin_basis` says how the pins got there: STAMPED (written by RiskService.rate),
--   BACKFILLED (this migration) or STAMPED_ON_MOVE (a legacy row whose PD pin was written by a
--   later override / modifier, whose other pins keep their BACKFILLED origin). `ratings.jurisdiction`
--   is added so a calibration preview can scope the book (rating_history already carries one).
--
-- SHAPE: ADD COLUMN only, every column NULLABLE, no rebuild and no DDL default. ratings and
--   rating_history are EXISTING, POPULATED tables, and a fresh-stack regression cannot see a
--   failure here. The integrator MUST run scripts/e2e_flyway_migration.py against a populated
--   ./data AND scripts/e2e_upgrade_migration.py Stage A (the only harness that boots the CURRENT
--   build, this migration included, over a copy of a populated pre-V109.15 ./data), then check on
--   that copy that every pre-existing ratings / rating_history column is byte-identical and that
--   the PD pins equal the pdSource parse. Both harnesses own the stack lifecycle: integrator-only.
--
-- VERSION: V109.15. risk-service's floor is V109.10 (unit 3a, applied to live databases first), and
--   out-of-order=false + validate-on-migrate=true make anything sorting below an applied version a hard
--   startup failure, so this unit takes V109.15 — strictly ABOVE V109.10 (it was drafted as V109 and
--   renumbered before it was applied anywhere). V109.10's own header still says "V109 is claimed by
--   3b-risk and must apply first": that comment is deliberately NOT edited, because Flyway's checksum
--   covers comments and V109.10 is already applied on live databases — editing it would fail
--   validate-on-migrate there. Read it as: 3b-risk's pins are V109.15 and apply AFTER V109.10.
--   The review ledger moves plan phase 3c to V109.20 and 3e to V109.30; both sort above this file.
--
-- BACKFILL (truthful or NULL, never invented):
--   * jurisdiction <- the rating's own PROPOSED history row, written in the same transaction as
--     the rating row by RiskService.rate (recordProposed(saved, prior, in.jurisdiction())).
--   * pins are parsed from the score_breakdown provenance strings RatingEngine writes:
--     pdSource / lgdSource / scorecardSource = '<code> v<digits>' (scorecardSource may also be the
--     literal BUILT_IN -> ('BUILT_IN', 0)). Anything that does not parse EXACTLY stays NULL.
--     json_extract is guarded by json_valid, so a malformed breakdown cannot abort startup.
--   * the ratings PD pin is written ONLY for rows never moved by a human (overridden = 0 and
--     grade_moved_by IS NULL): a pre-V109 override / modifier remapped the PD through whatever pack
--     was active THEN, which the text cannot reveal. Such a row keeps its LGD / scorecard pins.
--     The pack it was RATED under is still known: its PROPOSED history row is PD-pinned below, and
--     PinnedPdPackResolver remaps a later movement through it (basis PINNED_SCORING_PACK).
--   * rating_history: the PD pin only on PROPOSED rows (a PROPOSED row's PD is the scoring PD,
--     whatever happened later). LGD / scorecard / model pins on every row with a rating_id.
--   * model_key / model_version only where gradeSource = MODEL_OF_RECORD and the breakdown's
--     modelOfRecord block carries a text key and an integer version.
--   * calibration_source only as BUILT_IN where the PD pack version is 0 (ConfigClient's outage
--     fallback). RULE_PACK, AUTOSCORING and PARTIAL_PACK are NOT inferable from the text and stay
--     NULL. pd_pack_id is never backfilled: the text carries no id. calibration_ref stays NULL.
--   * pin_basis = BACKFILLED wherever any pin was written.
--
-- COST: the staging tables carry an index on their join key, so every correlated update is a
--   keyed lookup (O(n log n) overall), not a scan per row — this runs inside Flyway's startup
--   transaction and must not outrun run-all.sh's health gate on a production-sized book.

-- 1. Pin columns on ratings.
ALTER TABLE ratings ADD COLUMN jurisdiction varchar(20);
ALTER TABLE ratings ADD COLUMN pd_pack_id bigint;
ALTER TABLE ratings ADD COLUMN pd_pack_code varchar(100);
ALTER TABLE ratings ADD COLUMN pd_pack_version integer;
ALTER TABLE ratings ADD COLUMN lgd_pack_code varchar(100);
ALTER TABLE ratings ADD COLUMN lgd_pack_version integer;
ALTER TABLE ratings ADD COLUMN scorecard_pack_code varchar(100);
ALTER TABLE ratings ADD COLUMN scorecard_pack_version integer;
ALTER TABLE ratings ADD COLUMN model_key varchar(80);
ALTER TABLE ratings ADD COLUMN model_version integer;
ALTER TABLE ratings ADD COLUMN calibration_source varchar(40);
ALTER TABLE ratings ADD COLUMN calibration_ref varchar(120);
ALTER TABLE ratings ADD COLUMN pin_basis varchar(20);

-- 2. The same pins on rating_history (jurisdiction exists since V3).
ALTER TABLE rating_history ADD COLUMN pd_pack_id bigint;
ALTER TABLE rating_history ADD COLUMN pd_pack_code varchar(100);
ALTER TABLE rating_history ADD COLUMN pd_pack_version integer;
ALTER TABLE rating_history ADD COLUMN lgd_pack_code varchar(100);
ALTER TABLE rating_history ADD COLUMN lgd_pack_version integer;
ALTER TABLE rating_history ADD COLUMN scorecard_pack_code varchar(100);
ALTER TABLE rating_history ADD COLUMN scorecard_pack_version integer;
ALTER TABLE rating_history ADD COLUMN model_key varchar(80);
ALTER TABLE rating_history ADD COLUMN model_version integer;
ALTER TABLE rating_history ADD COLUMN calibration_source varchar(40);
ALTER TABLE rating_history ADD COLUMN calibration_ref varchar(120);
ALTER TABLE rating_history ADD COLUMN pin_basis varchar(20);

-- 3. Indexes (mirrored as documentation on the Rating entity's @Table).
CREATE INDEX idx_rating_pd_pin ON ratings (pd_pack_code, pd_pack_version);
CREATE INDEX idx_rating_jur ON ratings (jurisdiction);

-- 4. B1 jurisdiction: the LATEST PROPOSED history row of each rating (same transaction as the row).
CREATE TEMP TABLE v109_jur AS
SELECT h.rating_id AS rid, h.jurisdiction AS jur
  FROM rating_history h
  JOIN (SELECT rating_id, MAX(id) AS mid
          FROM rating_history
         WHERE event_type = 'PROPOSED' AND rating_id IS NOT NULL
         GROUP BY rating_id) m
    ON m.mid = h.id;
CREATE INDEX v109_jur_rid ON v109_jur (rid);

UPDATE ratings SET jurisdiction = (SELECT j.jur FROM v109_jur j WHERE j.rid = ratings.id);

-- 5. B2 staging: the provenance strings, extracted only from VALID json.
CREATE TEMP TABLE v109_src AS
SELECT id,
       CASE WHEN json_valid(score_breakdown) THEN json_extract(score_breakdown, '$.pdSource') END                 AS pd_src,
       CASE WHEN json_valid(score_breakdown) THEN json_extract(score_breakdown, '$.lgdSource') END                AS lgd_src,
       CASE WHEN json_valid(score_breakdown) THEN json_extract(score_breakdown, '$.scorecardSource') END          AS sc_src,
       CASE WHEN json_valid(score_breakdown) THEN json_extract(score_breakdown, '$.gradeSource') END              AS grade_src,
       CASE WHEN json_valid(score_breakdown) THEN json_extract(score_breakdown, '$.modelOfRecord.modelKey') END     AS mor_key,
       CASE WHEN json_valid(score_breakdown) THEN json_extract(score_breakdown, '$.modelOfRecord.modelVersion') END AS mor_ver,
       (overridden = 0 AND grade_moved_by IS NULL) AS unmoved
  FROM ratings;

-- 6. B2 parse: '<code> v<digits>' with exactly ONE space, a non-empty code, a 'v' right after the
--    space and 1..9 digits after it (9 keeps the CAST inside a Java int). Anything else is NULL.
CREATE TEMP TABLE v109_parsed AS
SELECT id, unmoved, grade_src, mor_key, mor_ver,
  CASE WHEN typeof(pd_src) = 'text' AND length(pd_src) - length(replace(pd_src, ' ', '')) = 1
             AND instr(pd_src, ' ') > 1
             AND substr(pd_src, instr(pd_src, ' ') + 1, 1) = 'v'
             AND length(substr(pd_src, instr(pd_src, ' ') + 2)) BETWEEN 1 AND 9
             AND substr(pd_src, instr(pd_src, ' ') + 2) NOT GLOB '*[^0-9]*'
       THEN substr(pd_src, 1, instr(pd_src, ' ') - 1) END AS pd_code,
  CASE WHEN typeof(pd_src) = 'text' AND length(pd_src) - length(replace(pd_src, ' ', '')) = 1
             AND instr(pd_src, ' ') > 1
             AND substr(pd_src, instr(pd_src, ' ') + 1, 1) = 'v'
             AND length(substr(pd_src, instr(pd_src, ' ') + 2)) BETWEEN 1 AND 9
             AND substr(pd_src, instr(pd_src, ' ') + 2) NOT GLOB '*[^0-9]*'
       THEN CAST(substr(pd_src, instr(pd_src, ' ') + 2) AS INTEGER) END AS pd_ver,
  CASE WHEN typeof(lgd_src) = 'text' AND length(lgd_src) - length(replace(lgd_src, ' ', '')) = 1
             AND instr(lgd_src, ' ') > 1
             AND substr(lgd_src, instr(lgd_src, ' ') + 1, 1) = 'v'
             AND length(substr(lgd_src, instr(lgd_src, ' ') + 2)) BETWEEN 1 AND 9
             AND substr(lgd_src, instr(lgd_src, ' ') + 2) NOT GLOB '*[^0-9]*'
       THEN substr(lgd_src, 1, instr(lgd_src, ' ') - 1) END AS lgd_code,
  CASE WHEN typeof(lgd_src) = 'text' AND length(lgd_src) - length(replace(lgd_src, ' ', '')) = 1
             AND instr(lgd_src, ' ') > 1
             AND substr(lgd_src, instr(lgd_src, ' ') + 1, 1) = 'v'
             AND length(substr(lgd_src, instr(lgd_src, ' ') + 2)) BETWEEN 1 AND 9
             AND substr(lgd_src, instr(lgd_src, ' ') + 2) NOT GLOB '*[^0-9]*'
       THEN CAST(substr(lgd_src, instr(lgd_src, ' ') + 2) AS INTEGER) END AS lgd_ver,
  CASE WHEN sc_src = 'BUILT_IN' THEN 'BUILT_IN'
       WHEN typeof(sc_src) = 'text' AND length(sc_src) - length(replace(sc_src, ' ', '')) = 1
             AND instr(sc_src, ' ') > 1
             AND substr(sc_src, instr(sc_src, ' ') + 1, 1) = 'v'
             AND length(substr(sc_src, instr(sc_src, ' ') + 2)) BETWEEN 1 AND 9
             AND substr(sc_src, instr(sc_src, ' ') + 2) NOT GLOB '*[^0-9]*'
       THEN substr(sc_src, 1, instr(sc_src, ' ') - 1) END AS sc_code,
  CASE WHEN sc_src = 'BUILT_IN' THEN 0
       WHEN typeof(sc_src) = 'text' AND length(sc_src) - length(replace(sc_src, ' ', '')) = 1
             AND instr(sc_src, ' ') > 1
             AND substr(sc_src, instr(sc_src, ' ') + 1, 1) = 'v'
             AND length(substr(sc_src, instr(sc_src, ' ') + 2)) BETWEEN 1 AND 9
             AND substr(sc_src, instr(sc_src, ' ') + 2) NOT GLOB '*[^0-9]*'
       THEN CAST(substr(sc_src, instr(sc_src, ' ') + 2) AS INTEGER) END AS sc_ver
  FROM v109_src;
CREATE INDEX v109_parsed_id ON v109_parsed (id);

-- 7. B3 ratings.
UPDATE ratings SET
  pd_pack_code = (SELECT CASE WHEN p.unmoved THEN p.pd_code END FROM v109_parsed p WHERE p.id = ratings.id),
  pd_pack_version = (SELECT CASE WHEN p.unmoved AND p.pd_code IS NOT NULL THEN p.pd_ver END
                       FROM v109_parsed p WHERE p.id = ratings.id),
  lgd_pack_code = (SELECT p.lgd_code FROM v109_parsed p WHERE p.id = ratings.id),
  lgd_pack_version = (SELECT CASE WHEN p.lgd_code IS NOT NULL THEN p.lgd_ver END FROM v109_parsed p WHERE p.id = ratings.id),
  scorecard_pack_code = (SELECT p.sc_code FROM v109_parsed p WHERE p.id = ratings.id),
  scorecard_pack_version = (SELECT CASE WHEN p.sc_code IS NOT NULL THEN p.sc_ver END FROM v109_parsed p WHERE p.id = ratings.id),
  model_key = (SELECT CASE WHEN p.grade_src = 'MODEL_OF_RECORD' AND typeof(p.mor_key) = 'text' THEN p.mor_key END
                 FROM v109_parsed p WHERE p.id = ratings.id),
  model_version = (SELECT CASE WHEN p.grade_src = 'MODEL_OF_RECORD' AND typeof(p.mor_key) = 'text'
                                AND typeof(p.mor_ver) = 'integer' THEN p.mor_ver END
                     FROM v109_parsed p WHERE p.id = ratings.id);

UPDATE ratings SET calibration_source = 'BUILT_IN' WHERE pd_pack_version = 0;
UPDATE ratings SET pin_basis = 'BACKFILLED'
 WHERE pd_pack_code IS NOT NULL OR lgd_pack_code IS NOT NULL OR scorecard_pack_code IS NOT NULL
    OR model_key IS NOT NULL;

-- 8. B4 rating_history (keyed on the rating the transition acted on).
UPDATE rating_history SET
  pd_pack_code = (SELECT CASE WHEN rating_history.event_type = 'PROPOSED' THEN p.pd_code END
                    FROM v109_parsed p WHERE p.id = rating_history.rating_id),
  pd_pack_version = (SELECT CASE WHEN rating_history.event_type = 'PROPOSED' AND p.pd_code IS NOT NULL THEN p.pd_ver END
                       FROM v109_parsed p WHERE p.id = rating_history.rating_id),
  lgd_pack_code = (SELECT p.lgd_code FROM v109_parsed p WHERE p.id = rating_history.rating_id),
  lgd_pack_version = (SELECT CASE WHEN p.lgd_code IS NOT NULL THEN p.lgd_ver END
                        FROM v109_parsed p WHERE p.id = rating_history.rating_id),
  scorecard_pack_code = (SELECT p.sc_code FROM v109_parsed p WHERE p.id = rating_history.rating_id),
  scorecard_pack_version = (SELECT CASE WHEN p.sc_code IS NOT NULL THEN p.sc_ver END
                              FROM v109_parsed p WHERE p.id = rating_history.rating_id),
  model_key = (SELECT CASE WHEN p.grade_src = 'MODEL_OF_RECORD' AND typeof(p.mor_key) = 'text' THEN p.mor_key END
                 FROM v109_parsed p WHERE p.id = rating_history.rating_id),
  model_version = (SELECT CASE WHEN p.grade_src = 'MODEL_OF_RECORD' AND typeof(p.mor_key) = 'text'
                                AND typeof(p.mor_ver) = 'integer' THEN p.mor_ver END
                     FROM v109_parsed p WHERE p.id = rating_history.rating_id)
 WHERE rating_id IS NOT NULL;

UPDATE rating_history SET calibration_source = 'BUILT_IN' WHERE pd_pack_version = 0;
UPDATE rating_history SET pin_basis = 'BACKFILLED'
 WHERE pd_pack_code IS NOT NULL OR lgd_pack_code IS NOT NULL OR scorecard_pack_code IS NOT NULL
    OR model_key IS NOT NULL;

-- 9. No staging object survives the migration (dropping a table drops its indexes).
DROP TABLE v109_parsed;
DROP TABLE v109_src;
DROP TABLE v109_jur;
