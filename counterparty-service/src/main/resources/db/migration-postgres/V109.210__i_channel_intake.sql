-- Theme I (W3 lane a): where a counterparty came from. source_channel is the CODE_VALUE/CHANNEL code of the channel whose
-- application intake created the prospect, source_external_ref the channel's OWN customer reference when it gave one
-- (otherwise NULL). intake_adopted_by / intake_adopted_at record the named person who adopted a channel prospect as its
-- maker (the obligor approval's SoD anchor, since the prospect's created_by is the channel's API client). All nullable:
-- every existing row stays NULL (read Not stated). One counterparty per (channel, customer ref): a unique index, which
-- admits any number of NULL pairs. Twin of the SQLite line (same version, same description):
-- scripts/check_migration_parity.py.
ALTER TABLE counterparties ADD COLUMN source_channel text;
ALTER TABLE counterparties ADD COLUMN source_external_ref text;
ALTER TABLE counterparties ADD COLUMN intake_adopted_by text;
ALTER TABLE counterparties ADD COLUMN intake_adopted_at timestamp(6) with time zone;
CREATE UNIQUE INDEX uq_counterparty_source_ref ON counterparties (source_channel NULLS FIRST, source_external_ref NULLS FIRST);
