-- V99.7.48: a CAD case records the credit decision it was opened for (lifecycle open item 303).
--
-- Until now a CAD case carried no decision id, so workflow-service could only bind a CAD act to its approval
-- cycle by TIME (the case's created_at against the APPROVAL stage's re-arm). The case now records the decision
-- itself: CadService sets it at open from the application's LATEST credit decision when that row is a sanction
-- (DECIDED APPROVE / CONDITIONAL_APPROVE — the row the CAD limit-release gate reads), and never moves it.
--
-- Nullable, no default: a case that cannot be tied to a decision keeps NULL, and NULL is the legacy rule's
-- signal (workflow keeps binding such a case by time). Nothing is invented.
ALTER TABLE cad_cases ADD COLUMN decision_id bigint;

-- Derived-only backfill, the rule CadService applies at open, replayed at the case's created time: the
-- application's NEWEST credit decision created at or before the case (created_at, then id) binds the case only
-- if it is DECIDED APPROVE / CONDITIONAL_APPROVE and was already decided at that time. A newer decision that was
-- still PENDING (a re-route), REFER or DECLINE at open means NULL — an older approval is never borrowed. A case
-- with no created time, or an application with any decision whose times are missing or stored differently from
-- the case's (which SQLite would not order truthfully): the column stays NULL.
UPDATE cad_cases SET decision_id = (
    SELECT d.id FROM credit_decisions d
     WHERE d.id = (SELECT n.id FROM credit_decisions n
                    WHERE n.application_reference = cad_cases.application_ref
                      AND n.created_at <= cad_cases.created_at
                    ORDER BY n.created_at DESC, n.id DESC
                    LIMIT 1)
       AND d.status = 'DECIDED'
       AND d.outcome IN ('APPROVE', 'CONDITIONAL_APPROVE')
       AND d.decided_at IS NOT NULL
       AND typeof(d.decided_at) = typeof(cad_cases.created_at)
       AND d.decided_at <= cad_cases.created_at)
 WHERE decision_id IS NULL
   AND created_at IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM credit_decisions x
                    WHERE x.application_reference = cad_cases.application_ref
                      AND (x.created_at IS NULL OR typeof(x.created_at) <> typeof(cad_cases.created_at)));
