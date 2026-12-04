#!/bin/bash
# pg-replica (G1): on first start, clone pg-primary with pg_basebackup -R (which writes standby.signal and
# primary_conninfo), then run as a hot standby streaming from it. Promote it in a failover with
#   docker compose exec pg-replica su postgres -c "pg_ctl promote -D /var/lib/postgresql/data"
# (docs/DEPLOYMENT-HA-DR.md §6); the services' multi-host URL finds the new primary by itself.
set -euo pipefail
PGDATA=/var/lib/postgresql/data
PRIMARY="${HELIX_PG_PRIMARY_HOST:-pg-primary}"
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  until pg_isready -h "$PRIMARY" -p 5432 -U replicator; do sleep 2; done
  mkdir -p "$PGDATA"
  chown postgres:postgres "$PGDATA"
  chmod 700 "$PGDATA"
  su postgres -c "PGPASSWORD='$PGPASSWORD' pg_basebackup -h '$PRIMARY' -p 5432 -U replicator -D '$PGDATA' -X stream -R -P"
fi
exec su postgres -c "postgres -D '$PGDATA' -c config_file=/etc/helix/postgresql.conf -c hba_file=/etc/helix/pg_hba.conf"
