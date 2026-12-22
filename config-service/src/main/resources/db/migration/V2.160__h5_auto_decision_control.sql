-- BDB H.5: the automated-decision kill switch AUTO_DECISION_CONTROL absorbs the week-1 AUTO_DECISION_SUSPENSION
-- register, so there is ONE source of truth for "is this automated lane suspended".
--   1. every ACTIVE AUTO_DECISION_SUSPENSION record is copied, payload verbatim plus its scope, into ONE ACTIVE
--      AUTO_DECISION_CONTROL record keyed by its scope (PACK:<pack>, or SCHEME:<scheme>@<pack> when it named a scheme;
--      a record naming no pack, which week 1 refused, would map to ALL: wider, never narrower);
--      when two ACTIVE legacy records map to one scope, a suspending one wins over a lifting one (the week-1 reader
--      treated ANY suspending record as a suspension, so this keeps the lane exactly as suspended as it was), then the
--      newest (highest id);
--   2. the legacy ACTIVE records go INACTIVE and any legacy PENDING ones REJECTED (the type is refused at submit and
--      approval from this release), each stamped with the reason.
-- Nothing else is touched. A fresh database holds no legacy record, so this is a no-op there.
INSERT INTO master_records (checker, checker_at, comment, created_at, jurisdiction, maker, maker_at, master_type,
                            payload, record_key, status, updated_at, version)
SELECT s.checker, s.checker_at,
       'Absorbed from AUTO_DECISION_SUSPENSION/' || s.record_key || ' v' || s.version || ' (H.5 kill switch, V2.160)',
       s.created_at, NULL, s.maker, s.maker_at, 'AUTO_DECISION_CONTROL',
       json_set(s.payload, '$.scope',
                CASE WHEN COALESCE(TRIM(json_extract(s.payload, '$.schemeCode')), '') <> '' THEN 'SCHEME' WHEN COALESCE(TRIM(json_extract(s.payload, '$.packCode')), '') <> '' THEN 'PACK' ELSE 'ALL' END),
       CASE WHEN COALESCE(TRIM(json_extract(s.payload, '$.schemeCode')), '') <> ''
            THEN 'SCHEME:' || COALESCE(TRIM(json_extract(s.payload, '$.schemeCode')), '') || CASE WHEN COALESCE(TRIM(json_extract(s.payload, '$.packCode')), '') <> '' THEN '@' || COALESCE(TRIM(json_extract(s.payload, '$.packCode')), '') ELSE '' END
            WHEN COALESCE(TRIM(json_extract(s.payload, '$.packCode')), '') <> '' THEN 'PACK:' || COALESCE(TRIM(json_extract(s.payload, '$.packCode')), '')
            ELSE 'ALL' END,
       'ACTIVE', s.updated_at, 1
FROM master_records s
WHERE s.master_type = 'AUTO_DECISION_SUSPENSION' AND s.status = 'ACTIVE'
  AND NOT EXISTS (
      SELECT 1 FROM master_records t
      WHERE t.master_type = 'AUTO_DECISION_SUSPENSION' AND t.status = 'ACTIVE'
        AND (CASE WHEN json_extract(t.payload, '$.suspended') = 1 THEN 1 ELSE 0 END > CASE WHEN json_extract(s.payload, '$.suspended') = 1 THEN 1 ELSE 0 END
             OR (CASE WHEN json_extract(t.payload, '$.suspended') = 1 THEN 1 ELSE 0 END = CASE WHEN json_extract(s.payload, '$.suspended') = 1 THEN 1 ELSE 0 END
                 AND t.id > s.id))
        AND COALESCE(TRIM(json_extract(t.payload, '$.packCode')), '') = COALESCE(TRIM(json_extract(s.payload, '$.packCode')), '')
        AND COALESCE(TRIM(json_extract(t.payload, '$.schemeCode')), '') = COALESCE(TRIM(json_extract(s.payload, '$.schemeCode')), ''));

UPDATE master_records
SET status = 'INACTIVE', comment = 'Absorbed into AUTO_DECISION_CONTROL (H.5 kill switch, V2.160)'
WHERE master_type = 'AUTO_DECISION_SUSPENSION' AND status = 'ACTIVE';

UPDATE master_records
SET status = 'REJECTED', checker = 'system.config-migration',
    comment = 'AUTO_DECISION_SUSPENSION is retired: use the AUTO_DECISION_CONTROL kill switch (H.5, V2.160)'
WHERE master_type = 'AUTO_DECISION_SUSPENSION' AND status = 'PENDING_APPROVAL';
