-- LIFECYCLE-PLAN §2.1 / §8: the application status states its BASIS — who wrote it and on what evidence.
--   status_basis         ORIGINATION (create / spread / a human WITHDRAWN) | LIFECYCLE (derived from
--                        decision-service's history) | ADMIN_PATCH (the fenced test-stack fixture);
--                        NULL = a legacy row whose writer is unknown, stated as such.
--   status_decision_id   the credit decision of record a LIFECYCLE status was derived from.
--   status_changed_at    when the status last changed.
--   status_attributed_to the named actor the change is attributed to (routedBy / decidedBy / the withdrawer).
-- All four nullable, no backfill: legacy rows stay NULL and reconcile stamps them from evidence.
ALTER TABLE loan_applications ADD COLUMN status_basis varchar(20);
ALTER TABLE loan_applications ADD COLUMN status_decision_id bigint;
ALTER TABLE loan_applications ADD COLUMN status_changed_at timestamp;
ALTER TABLE loan_applications ADD COLUMN status_attributed_to varchar(80);
