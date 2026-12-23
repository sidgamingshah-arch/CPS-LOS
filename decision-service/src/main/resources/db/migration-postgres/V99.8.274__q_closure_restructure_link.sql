-- BDB week 4 lane a (Theme Q A5): a RESTRUCTURED closure cites the restructure link and the restructuring deal. Two
-- nullable columns on facility_closures; every existing row reads NULL (not recorded then). Twin of the SQLite line
-- (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE facility_closures ADD COLUMN restructure_link_id bigint;
ALTER TABLE facility_closures ADD COLUMN restructuring_application_reference text;
