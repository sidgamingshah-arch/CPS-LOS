-- V99.7.48: a CAD case records the credit decision it was opened for (lifecycle open item 303).
--
-- Until now a CAD case carried no decision id, so workflow-service could only bind a CAD act to its approval
-- cycle by TIME (the case's created_at against the APPROVAL stage's re-arm). The case now records the decision
-- itself: CadService sets it at open from the application's sanction of record, and never moves it afterwards.
--
-- Nullable, no default: a case that cannot be tied to a decision keeps NULL, and NULL is the legacy rule's
-- signal (workflow keeps binding such a case by time). Nothing is invented.
ALTER TABLE cad_cases ADD COLUMN decision_id bigint;

-- Derived-only backfill, the rule CadService applies at open: the newest (decided_at, then id) DECIDED
-- APPROVE / CONDITIONAL_APPROVE credit decision of the case's OWN application whose decided time is at or
-- before the case's created time. No such decision, a case or decision with no recorded time, or two times
-- not stored the same way (which SQLite would not order truthfully): the column stays NULL.
UPDATE cad_cases SET decision_id = (
    SELECT d.id FROM credit_decisions d
     WHERE d.application_reference = cad_cases.application_ref
       AND d.status = 'DECIDED'
       AND upper(d.outcome) IN ('APPROVE', 'CONDITIONAL_APPROVE')
       AND d.decided_at IS NOT NULL
       AND typeof(d.decided_at) = typeof(cad_cases.created_at)
       AND d.decided_at <= cad_cases.created_at
     ORDER BY d.decided_at DESC, d.id DESC
     LIMIT 1)
 WHERE decision_id IS NULL
   AND created_at IS NOT NULL;
