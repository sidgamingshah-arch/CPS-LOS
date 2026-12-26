-- BDB week 4 lane e (Theme T2, review e-r2-2): the buyerId a commodity order named, recorded with the order, so every
-- re-send names the same buyer and an ownership confirmation is compared with it, never with a COMMODITY_BROKER record
-- edited since. Nullable, no backfill: a trade ordered before this reads the record as it stands, as before.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
ALTER TABLE commodity_trades ADD COLUMN ordered_buyer_id varchar(200);
