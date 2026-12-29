#!/bin/sh
# Runs once, when the Postgres data volume is first initialized.
# Creates the least-privilege role the API connects as. Migrations (run as the owner) grant it
# table privileges. It is not a superuser and cannot bypass row-level security.
set -eu

if [ -z "${NIMBORA_APP_DB_PASSWORD:-}" ]; then
  echo "NIMBORA_APP_DB_PASSWORD is required" >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="$NIMBORA_APP_DB_PASSWORD" <<'SQL'
CREATE ROLE nimbora_app LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE
  PASSWORD :'app_password';
SQL
