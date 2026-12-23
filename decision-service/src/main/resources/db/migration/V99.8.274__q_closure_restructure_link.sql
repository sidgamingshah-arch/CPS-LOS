-- BDB week 4 lane a (Theme Q A5): a RESTRUCTURED closure cites the restructure link and the restructuring deal. Two
-- nullable columns on facility_closures; every existing row reads NULL (not recorded then). Twin of the PostgreSQL line.
ALTER TABLE facility_closures ADD COLUMN restructure_link_id bigint;
ALTER TABLE facility_closures ADD COLUMN restructuring_application_reference varchar(60);
