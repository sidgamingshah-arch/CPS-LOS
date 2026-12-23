-- Theme Q (NPA_STAGING pack): every new ecl_results row pins the staging rules it was computed under — the basis
-- (PROVISIONING_KEYS / NPA_STAGING / NPA_STAGING_UNREADABLE / NPA_STAGING_INVALID) and, on the NPA_STAGING path,
-- the pack's code and version. NULLABLE on purpose: a row written before this migration has no truthful value and
-- reads "not recorded". Twin of the PostgreSQL line (same version, same description).
ALTER TABLE ecl_results ADD COLUMN staging_basis varchar(40);
ALTER TABLE ecl_results ADD COLUMN staging_pack_code varchar(120);
ALTER TABLE ecl_results ADD COLUMN staging_pack_version integer;
