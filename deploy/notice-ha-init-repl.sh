#!/usr/bin/env bash
set -euo pipefail
printf '\nhost replication notice_repl 127.0.0.1/32 scram-sha-256\n' >> "$PGDATA/pg_hba.conf"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v repl_secret="$REPL_SECRET" <<'SQL'
CREATE ROLE notice_repl WITH LOGIN REPLICATION PASSWORD :'repl_secret';
SQL
