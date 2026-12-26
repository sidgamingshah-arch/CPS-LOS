-- U3 lane e (India adapters I): the wire mapping a provider call was made through, when the provider's governed
-- EXTERNAL_DATA_PROVIDER record names one (payload.wireMapping, a code of helix-common ingest/wire/ExternalDataWires),
-- stated as "<code>@<adapterVersion>" (the bare code when the record names a mapping this release does not ship). The
-- landed record copies it. Both columns are nullable and stay NULL for every existing row and for every call to a
-- provider that speaks the canonical helix.external-data.request/1 contract, so no row changes. A code, never personal
-- data. Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE external_data_calls ADD COLUMN wire_mapping varchar(80);
ALTER TABLE external_data_records ADD COLUMN wire_mapping varchar(80);
