-- R9-J follow-up — additive columns from the code review of the ICR country review.
--
-- Deliberately a SEPARATE migration rather than an edit to V2.10: V2.10 may already have been
-- applied to a live decision.db, and Flyway runs with validate-on-migrate=true, so editing it in
-- place would abort startup with a checksum mismatch. Never edit an applied migration.
--
-- Every column here is NULLABLE, so ADD COLUMN is safe on a table that already holds rows (SQLite
-- refuses ADD COLUMN ... NOT NULL without a DDL default).
--
--   application_status      the tagged deal's own status, quoted from origination. A terminal deal
--                           (DECLINED / WITHDRAWN / CLOSED ...) is still SHOWN in the review but
--                           can never be renewed — without this the review would quote a dead FI
--                           line as live and roll its expiry forward.
--   limit_node_status       the obligor limit node's status (ACTIVE / FROZEN / CLOSED). A frozen or
--                           closed line is never rolled forward.
--   outstanding_instruction what the sanctioned outcome instructs but this renewal did NOT push to
--                           the line of record (a REPRICE / REDUCE amount or rate, executed through
--                           the facility-amendment engine; or a child expiry that could not be
--                           carried forward). Keeps `applied` from overstating what moved.
--   deal_count              on the review: how many tagged DEALS it covers, where fi_count now
--                           counts DISTINCT institutions. One FI can hold several FI_ICR-tagged
--                           deals (origination's copy-from clones the structure type), so the two
--                           numbers answer different questions and must not be conflated.

ALTER TABLE icr_review_lines ADD COLUMN application_status varchar(30);
ALTER TABLE icr_review_lines ADD COLUMN limit_node_status varchar(20);
ALTER TABLE icr_review_lines ADD COLUMN outstanding_instruction varchar(500);

ALTER TABLE icr_country_reviews ADD COLUMN deal_count integer;
