-- BDB H.7 review fix (W3 lane a): the facts an evaluated channel REFER was formed on, as a SHA-256 hex digest, so a
-- repeat on the same facts within the window is answered from that evaluation without taking the credit-route lock.
-- One new nullable column; an existing row reads NULL (never short-circuited). Twin of the PostgreSQL line (same
-- version, same description): scripts/check_migration_parity.py.
ALTER TABLE channel_decisions ADD COLUMN facts_key varchar(64);
