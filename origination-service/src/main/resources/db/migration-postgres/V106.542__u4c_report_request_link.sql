-- U4 lane c (Tier 2 item 9): a received third-party report names the report request it answers.
-- Nullable, no default: every existing report answers no request (NULL), never a made-up id.
ALTER TABLE third_party_reports ADD COLUMN request_id bigint;
CREATE INDEX idx_tpr_request ON third_party_reports (request_id NULLS FIRST);
