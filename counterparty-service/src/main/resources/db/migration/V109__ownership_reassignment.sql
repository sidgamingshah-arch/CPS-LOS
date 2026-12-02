-- RM reassignment (owner decision, 2026-12-02): "the deal's own RM can withdraw, but there has to be a reassign
-- feature in case the RM is unavailable or has left the organisation".
--
-- ownership_assignments gains three nullable columns. No truthful default exists for a row written before this
-- migration, so none is invented: a legacy row reads NULL (no reason recorded, no batch, decider not recorded).
--   reason      — why an RM head moved the counterparty (REASSIGN only): RM_UNAVAILABLE | RM_LEFT_ORGANISATION |
--                 PORTFOLIO_REBALANCE
--   batch_ref   — the book reassignment the row belongs to ("move every counterparty of RM X to RM Y"), else NULL
--   decided_by  — the person who accepted / rejected the transfer, or the RM head whose reassignment superseded it
-- The status set widens by one value, SUPERSEDED (a pending transfer an RM head's reassignment replaced); the column
-- is varchar(20) with no CHECK, so no rebuild is needed.
ALTER TABLE ownership_assignments ADD COLUMN reason varchar(40);
ALTER TABLE ownership_assignments ADD COLUMN batch_ref varchar(40);
ALTER TABLE ownership_assignments ADD COLUMN decided_by varchar(255);
CREATE INDEX idx_ownership_batch on ownership_assignments (batch_ref);
CREATE INDEX idx_ownership_status on ownership_assignments (status);
