-- BDB week 4 lane a, integration review a-r2-3: the moment an approval's call to limit-service's closure door failed
-- without an answer, so a reject waits for limit-service's outcome. One nullable column on facility_closures; every
-- existing row reads NULL (no call in doubt). Twin of the PostgreSQL line (same version, same description).
ALTER TABLE facility_closures ADD COLUMN limit_in_doubt_at timestamp;
