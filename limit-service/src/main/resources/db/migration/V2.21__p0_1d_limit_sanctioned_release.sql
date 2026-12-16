-- P0-1d: SANCTIONED limit nodes and the named-human release SANCTIONED -> ACTIVE.
--
-- All three columns are NULLABLE, with no backfill, on purpose:
--   * release_required  NULL on every row built before this migration (and on every row built while
--                       the pack key release_required_for_utilisation is absent / false). Such a row
--                       was created ACTIVE and never needs a release; NULL reads as "not required".
--   * released_by       the named human who moved the node SANCTIONED -> ACTIVE; NULL until then.
--   * released_at       when they did.
-- There is no truthful default to invent for a release that never happened, so none is written.
ALTER TABLE limit_nodes ADD COLUMN release_required boolean;
ALTER TABLE limit_nodes ADD COLUMN released_by varchar(120);
ALTER TABLE limit_nodes ADD COLUMN released_at timestamp;
