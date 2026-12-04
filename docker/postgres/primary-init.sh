#!/bin/bash
# First start of pg-primary only (docker-entrypoint-initdb.d): the platform database and the replication role (G1).
#
#   * database `helix`, UTF8 with the C collation — strings sort in byte order, exactly as SQLite sorts them
#     (an ORDER BY on a reference or a name returns the same order on both stores);
#   * the role `replicator` (REPLICATION) the standby streams as — its password from HELIX_PG_REPLICATION_PASSWORD;
#   * no schemas here: each service's Flyway creates and owns its own schema (config, counterparty, origination, risk,
#     decision, portfolio, copilot, limits, workflow) on first boot.
set -euo pipefail
: "${HELIX_PG_REPLICATION_PASSWORD:?HELIX_PG_REPLICATION_PASSWORD is required}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE DATABASE helix TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' OWNER ${POSTGRES_USER};
CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD '${HELIX_PG_REPLICATION_PASSWORD}';
SQL
