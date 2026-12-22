-- BDB H.5: the automated-decision kill switch AUTO_DECISION_CONTROL absorbs the week-1 AUTO_DECISION_SUSPENSION
-- register (PostgreSQL twin of the SQLite migration; same rows, same keys). See the SQLite line for the rules.
INSERT INTO master_records (checker, checker_at, comment, created_at, jurisdiction, maker, maker_at, master_type,
                            payload, record_key, status, updated_at, version)
SELECT s.checker, s.checker_at,
       'Absorbed from AUTO_DECISION_SUSPENSION/' || s.record_key || ' v' || s.version || ' (H.5 kill switch, V2.160)',
       s.created_at, NULL, s.maker, s.maker_at, 'AUTO_DECISION_CONTROL',
       (s.payload::jsonb || jsonb_build_object('scope',
            CASE WHEN COALESCE(TRIM(s.payload::jsonb ->> 'schemeCode'), '') <> '' THEN 'SCHEME' WHEN COALESCE(TRIM(s.payload::jsonb ->> 'packCode'), '') <> '' THEN 'PACK' ELSE 'ALL' END))::text,
       CASE WHEN COALESCE(TRIM(s.payload::jsonb ->> 'schemeCode'), '') <> ''
            THEN 'SCHEME:' || COALESCE(TRIM(s.payload::jsonb ->> 'schemeCode'), '') || CASE WHEN COALESCE(TRIM(s.payload::jsonb ->> 'packCode'), '') <> '' THEN '@' || COALESCE(TRIM(s.payload::jsonb ->> 'packCode'), '') ELSE '' END
            WHEN COALESCE(TRIM(s.payload::jsonb ->> 'packCode'), '') <> '' THEN 'PACK:' || COALESCE(TRIM(s.payload::jsonb ->> 'packCode'), '')
            ELSE 'ALL' END,
       'ACTIVE', s.updated_at, 1
FROM master_records s
WHERE s.master_type = 'AUTO_DECISION_SUSPENSION' AND s.status = 'ACTIVE'
  AND NOT EXISTS (
      SELECT 1 FROM master_records t
      WHERE t.master_type = 'AUTO_DECISION_SUSPENSION' AND t.status = 'ACTIVE'
        AND (CASE WHEN (t.payload::jsonb ->> 'suspended') = 'true' THEN 1 ELSE 0 END > CASE WHEN (s.payload::jsonb ->> 'suspended') = 'true' THEN 1 ELSE 0 END
             OR (CASE WHEN (t.payload::jsonb ->> 'suspended') = 'true' THEN 1 ELSE 0 END = CASE WHEN (s.payload::jsonb ->> 'suspended') = 'true' THEN 1 ELSE 0 END
                 AND t.id > s.id))
        AND COALESCE(TRIM(t.payload::jsonb ->> 'packCode'), '') = COALESCE(TRIM(s.payload::jsonb ->> 'packCode'), '')
        AND COALESCE(TRIM(t.payload::jsonb ->> 'schemeCode'), '') = COALESCE(TRIM(s.payload::jsonb ->> 'schemeCode'), ''));

UPDATE master_records
SET status = 'INACTIVE', comment = 'Absorbed into AUTO_DECISION_CONTROL (H.5 kill switch, V2.160)'
WHERE master_type = 'AUTO_DECISION_SUSPENSION' AND status = 'ACTIVE';

UPDATE master_records
SET status = 'REJECTED', checker = 'system.config-migration',
    comment = 'AUTO_DECISION_SUSPENSION is retired: use the AUTO_DECISION_CONTROL kill switch (H.5, V2.160)'
WHERE master_type = 'AUTO_DECISION_SUSPENSION' AND status = 'PENDING_APPROVAL';
